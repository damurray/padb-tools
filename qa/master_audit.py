#!/usr/bin/env python3
r"""master_audit.py -- the MASTER AUDIT: an on-demand, slow, whole-surface consistency audit.

NOT part of the gate: it is in no tier, no suite list and no change map, and it never runs by itself.  It is RUNNABLE ONLY AFTER
A SUCCESSFUL GATE ON THE EXACT TREE: it refuses to start unless the gate ledger (qa/gate_ledger.py) holds a GREEN fast-tier or
full self-check whose fingerprint (HEAD + every tracked change + every untracked file) equals the tree as it is now.  There is no
override flag: edit anything after the gate and it refuses until the gate is run again.

What it audits, on SYNTHETIC data sets (known answers) and on a REAL data set (Harmonics, Env_Dataset2):

  STATS     every condition x frequency in the stat_summary and boxplot pages: n (DUTs), mean, sample std, min, max, quartiles and
            the per-DUT values, recomputed from the SOURCE rows with an independent implementation (pandas/numpy), not from the
            page's own code.  Both views also against each other.
  CROSS     the same (condition, frequency) must give the same n and mean in every plot type that shows it (scatter rows,
            stat_summary, boxplot, summary).
  BANDS     the named bands: the band edge rule (lo <= x < hi, the top band keeps its upper edge) partitions the data -- no row in
            two bands, none lost, edge values land in exactly one band -- and the counts agree between the source rows and
            every page that lists the same x values.
  CONTROLS  every control on every page (selects, checkboxes, range sliders, buttons that do not leave the page) is exercised;
            after each the page must have raised no error, kept a drawn plot (or said why it is empty), and -- for the scatter
            filters and frequency window -- the points drawn must equal the rows the independent oracle selects.  Controls that
            change nothing visible are LISTED (an inventory), not failed: some only restyle.

Output: a Markdown + JSON report under qa/audit_reports/ (git-ignored), and the exit code (0 clean, 1 findings, 2 refused).

Run:  py qa/master_audit.py                         # every data set, every pass
      py qa/master_audit.py --datasets syn1,syn2    # synthetic only (fast)
      py qa/master_audit.py --passes stats,cross    # chosen passes
      py qa/master_audit.py --list                  # what would run, and whether the gate allows it
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gate_ledger  # noqa: E402

REPORTS = Path(__file__).resolve().parent / "audit_reports"
HARM_CSV = Path(r"C:\temp\data\Harmonics_and_Subharmonics_Spec_Setting_Data2_run_results\padb\Harmonics_and_Subharmonics_Env_Dataset2.csv")
GATE_KINDS = ("selfcheck-fast", "selfcheck-full")      # the two kinds qa_selfcheck actually records

FINDINGS: list[dict] = []
INFO: list[dict] = []
COUNT = {"checks": 0}


# ----------------------------------------------------------------------------------------------------- guard
def registered_sources() -> dict[str, Path]:
    """Real data sets the user registered for the audit (padb_refdata, role 'audit'): name -> a CSV or PADB-style parquet.
    An entry whose file is missing or is not a PADB-style table is left out and said so by `registered_problems`."""
    sys.path.insert(0, str(HERE))
    import padb_refdata
    out = {}
    for e in padb_refdata.audit_entries():
        f = padb_refdata.facts(e)
        dp = f.get("data_path") or f.get("resolved_path")
        if f.get("exists") and not f.get("problems") and f.get("format") == "padb-style" and dp:
            out[e["name"]] = Path(dp)
    return out


def registered_problems() -> list[str]:
    sys.path.insert(0, str(HERE))
    import padb_refdata
    msgs = []
    for e in padb_refdata.audit_entries():
        f = padb_refdata.facts(e)
        if f.get("problems") or f.get("format") != "padb-style":
            msgs.append("%s: %s" % (e["name"], "; ".join(f.get("problems") or ["not a PADB-style table (convert a padbloader file to a job first)"])))
    return msgs


def default_datasets() -> str:
    """syn1, syn2 and every registered real set; with none registered, the built-in Harmonics path when it exists."""
    names = list(registered_sources())
    if not names and HARM_CSV.exists():
        names = ["harm"]
    return ",".join(["syn1", "syn2"] + names)


def guard() -> tuple[bool, str]:
    """(allowed, why).  Allowed only when a GREEN gate record has THIS tree's fingerprint."""
    fp = gate_ledger.fingerprint()
    seen = []
    for kind in GATE_KINDS:
        rec = gate_ledger.latest(kind)
        if not rec:
            continue
        seen.append("%s=%s" % (kind, rec.get("verdict")))
        same = rec.get("tree") == fp["tree"] and rec.get("head") == fp["head"]
        if rec.get("verdict") == "GREEN" and same:
            return True, "gate %s GREEN on this exact tree (head %s)" % (kind, fp["head"][:8])
    return False, ("no GREEN gate record matches this tree (%s; head %s, %s). Run the gate -- "
                   "`py qa/qa_selfcheck.py --tier fast --record` -- and do not edit anything after it."
                   % (", ".join(seen) or "ledger empty", fp["head"][:8], "uncommitted changes" if fp["dirty"] else "clean"))


# ----------------------------------------------------------------------------------------------------- helpers
def check(pass_, ds, view, name, ok, detail=""):
    COUNT["checks"] += 1
    if not ok:
        FINDINGS.append({"pass": pass_, "dataset": ds, "view": view, "check": name, "detail": str(detail)[:600]})
        print("  FINDING  [%s/%s/%s] %s -- %s" % (pass_, ds, view, name, str(detail)[:200]))


def info(pass_, ds, view, name, detail=""):
    INFO.append({"pass": pass_, "dataset": ds, "view": view, "check": name, "detail": str(detail)[:600]})


def parse_group(text: str) -> dict:
    """Independent Group parser: 'Key: value' pairs separated by 2+ whitespace (a newline counts).  PADB pads a value to the column
    width ('Frequency (MHz):  10'), which splits it into 'Frequency (MHz):' and '10': a fragment with no colon is the value of the
    key before it."""
    out = {}
    last = None
    for frag in re.split(r"\s{2,}|\n", str(text)):
        frag = frag.strip()
        if not frag:
            continue
        if ":" in frag:
            k, v = frag.split(":", 1)
            last = k.strip()
            out[last] = v.strip()
        elif last is not None and out.get(last) == "":
            out[last] = frag
    return out


def num_eq(a, b, tol=2e-4):
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) <= tol


# ----------------------------------------------------------------------------------------------------- data sets
def make_syn1(d: Path):
    """Two ALC states x two ports x three DUTs x seven frequencies x two repeats; the 150 MHz point sits ON a band edge."""
    import qa_viewer_ui as fx
    fx.make_fixture(d)
    return d / "fixture.parquet"


def make_syn2(d: Path):
    """Multi-temperature, odd repeats (3), a one-sided spec that steps, a failing DUT, an all-equal cell (std 0), a single-DUT cell,
    values exactly on the limit, and frequencies exactly on the band edges."""
    import numpy as np
    import pandas as pd
    rng = np.random.default_rng(20261219)
    rows = []
    freqs = [5.0, 100.0, 100.5, 250.0, 500.0, 500.0001, 900.0, 1000.0]       # 100 and 500 are band edges
    for temp in ("Room", "0.0 Deg C", "55.0 Deg C"):
        for mode in ("A", "B"):
            for si in range(5):
                ser = "SN%05d" % (10000 + si)
                if mode == "B" and si > 2:
                    continue                                              # mode B has only 3 DUTs
                for f in freqs:
                    for rep in range(3):
                        v = -70.0 - 0.01 * f + (3 if temp.startswith("55") else -2 if temp.startswith("0.0") else 0) + rng.normal(0, 1.2)
                        if si == 4 and mode == "A" and f == 900.0:
                            v = -40.0                                      # a failing DUT
                        if f == 1000.0:
                            v = -60.0                                      # all-equal cell, ON the limit
                        lim = -62.0 if f < 500 else -60.0
                        rows.append({"Group": "Mode: %s  Serial Number: %s  Frequency (MHz): %g" % (mode, ser, f),
                                     "Frequency (MHz)": f, "Harm (dBc)": round(float(v), 4), "Upper Limit": lim, "Test Step": temp})
    df = pd.DataFrame(rows)
    df = df[~((df["Test Step"] == "0.0 Deg C") & (df["Frequency (MHz)"] == 250.0) & df["Group"].str.contains("Mode: B") & ~df["Group"].str.contains("SN10000"))]   # a single-DUT cell
    df.to_parquet(d / "syn2.parquet")
    (d / "padb_viewer_bands.json").write_text(json.dumps({"unit": "MHz", "bands": [
        {"name": "Low", "lo": 0, "hi": 100}, {"name": "Mid", "lo": 100, "hi": 500}, {"name": "High", "lo": 500, "hi": 1000}]}))
    return d / "syn2.parquet"


def job_for(src: Path, out: Path, views: list[str], columns=None) -> dict:
    """The throwaway job the audit builds a data set's pages from. A source whose swept x is a 'Frequency Offset' column (phase noise)
    is given that axis label and unit, exactly as a real job has them: without them the build treats the offsets as an RF carrier,
    writes the SG6311A carrier bands (9 kHz and up) and the audit then judges the page against bands a real offset page never has."""
    job = {("csv_path" if src.suffix == ".csv" else "parquet_path"): str(src), "results_dir": str(out), "views": views,
           "publish_to": "", "spec_direction": "auto"}
    if columns is None and src.suffix == ".csv":
        import pandas as pd
        columns = list(pd.read_csv(src, nrows=0).columns)
    if columns:
        xc = x_column(columns)
        if "offset" in xc.lower():
            m = re.search(r"\(([A-Za-z]+)\)\s*$", xc)
            job["x_label"] = xc
            if m:
                job["x_unit"] = m.group(1)
    return job


def build_pages(src: Path, out: Path, views: list[str]) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    job = job_for(src, out, views)
    jp = out.parent / (out.name + "_v2_job.json")
    jp.write_text(json.dumps(job), encoding="utf-8")
    r = subprocess.run([sys.executable, str(HERE / "padb_v2.py"), str(jp), "--no-publish"], capture_output=True, text=True,
                       timeout=3600, cwd=str(HERE))
    pages = {}
    for v in views:
        hit = sorted(h for h in out.glob("*_%s.html" % v) if v != "summary" or not h.name.endswith("_stat_summary.html"))
        if hit:
            pages[v] = hit[0]
    if not pages:
        print("  [build failed] " + (r.stdout + r.stderr)[-400:])
    return pages


def serial_column(columns):
    """The standalone serial column, by the tool's own keywords (serial num/no, sn, unit id, dut id, or exactly 'serial')."""
    for c in columns:
        n = str(c).strip().lower()
        if n in ("serial", "sn", "s/n") or any(k in n for k in ("serial num", "serial no", "unit id", "dut id")):
            return c
    return None


def x_column(columns):
    """The swept x column: a carrier 'Frequency ...' column if there is one, else the 'Frequency Offset ...' column (phase noise:
    x is the offset, the carrier is a condition in Group), else the first column."""
    cols = list(columns)
    for c in cols:
        if "requency" in c and "Offset" not in c:
            return c
    for c in cols:
        if "requency" in c:
            return c
    return cols[0]


def load_source(src: Path, drop_blank=True):
    """The SOURCE rows as pandas, with the Group parsed by the independent parser: one row per measurement."""
    import pandas as pd
    df = pd.read_parquet(src) if src.suffix == ".parquet" else pd.read_csv(src)
    xcol = x_column(df.columns)
    vcol = next(c for c in df.columns if c not in ("Group", xcol, "Test Step", "Analysis Type", "Model(s)", "Algorithm -> Result", "Units")
                and not c.startswith("Upper") and not c.startswith("Lower") and pd.api.types.is_numeric_dtype(df[c]))
    g = df["Group"].map(parse_group)
    keys = sorted({k for d in g for k in d})
    for k in keys:
        df["_g_" + k] = g.map(lambda d, k=k: d.get(k))
    if "_g_Serial Number" not in df.columns:
        # padbloader-style / PADB tables keep the serial in its OWN column, not in Group; the tool reads that column, so the
        # oracle must too (otherwise every repeat and every DUT pools into one "unit" and n/mean/s all disagree).
        sc = serial_column(df.columns)
        if sc:
            df["_g_Serial Number"] = df[sc].astype(str)
            keys.append("Serial Number")
    xunit = "Hz" if "(Hz)" in xcol else "kHz" if "(kHz)" in xcol else "GHz" if "(GHz)" in xcol else "MHz"
    df = df.rename(columns={xcol: "_x", vcol: "_v"})
    df.attrs["xunit"] = xunit
    df["_x"] = df["_x"].astype(float)
    df["_v"] = df["_v"].astype(float)
    ul = next((c for c in df.columns if c.startswith("Upper Limit")), None)
    df["_hi"] = df[ul].map(lambda v: float(v) if str(v) not in ("", "nan", "NA") else float("nan")) if ul else float("nan")
    df["_temp"] = df["Test Step"] if "Test Step" in df.columns else "Room"
    # The instrument's 9.91E+37 "not a number" is no measurement. The audit's own rule is BROADER than the tool's on purpose
    # (any |value| > 1e30 is nonsense for an RF level), so a regression in the tool's narrow rule cannot hide from the audit.
    marker = df["_v"].abs() > NODATA_ABS
    n_marker = int(marker.sum())
    if drop_blank and n_marker:
        df.loc[marker, "_v"] = float("nan")
    blank = int(df["_v"].isna().sum())
    df.attrs["marker_rows"] = n_marker if drop_blank else 0
    if drop_blank and blank:
        # The tool draws and counts only rows that HOLD a measurement (a wide table keeps one serial's value per row and
        # leaves the rest blank), so the source the pages are judged against is the rows with a value.
        df = df[df["_v"].notna()].reset_index(drop=True)
    df.attrs["xunit"] = xunit
    df.attrs["blank_rows"] = blank if drop_blank else 0
    df.attrs["marker_rows"] = n_marker if drop_blank else 0
    return df, [k for k in keys]


NODATA_ABS = 1e30            # |value| beyond this is the instrument's "not a number" (9.91E+37), never a reading


def huge_cells(data: list, fkey: str = "freq_stats") -> list:
    """Cells of a page's statistics constant whose mean / SD / quartiles / any DUT value is beyond +-1e30 (never a real RF reading)."""
    return [(cd["condition"], fs["freq"]) for cd in data for fs in cd[fkey]
            if any(isinstance(fs.get(k), (int, float)) and abs(fs[k]) > NODATA_ABS for k in ("mean", "s", "q1", "q2", "q3"))
            or any(abs(d.get("v", 0)) > NODATA_ABS for d in fs.get("dut_vals", []))]


def value_close(page: float, src: float) -> bool:
    """A page value vs the source's: the page stores 4 decimals (abs 2e-4) and float32 (relative ~6e-8): either tolerance passes."""
    return abs(page - src) <= max(2e-4, 1e-6 * abs(src))


def dut_values(rows, dut_keys):
    """One value per DUT: repeats averaged first (the tool's DUT-averaging rule)."""
    rows = rows[rows["_v"].notna()]   # a row with no measurement is no measurement (a DUT with only blanks is not a DUT there)
    if not len(rows):
        return {}
    return rows.groupby(dut_keys)["_v"].mean().to_dict()


def oracle_stats(vals: list[float]):
    import numpy as np
    a = np.array(sorted(vals), dtype=float)
    n = len(a)
    return {"n": n, "mean": float(a.mean()), "s": float(a.std(ddof=1)) if n > 1 else 0.0, "min": float(a.min()), "max": float(a.max()),
            "q2": float(np.percentile(a, 50)), "q1": float(np.percentile(a, 25)), "q3": float(np.percentile(a, 75))}


# ----------------------------------------------------------------------------------------------------- browser
class Browser:
    def __init__(self):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        self.b = self.pw.chromium.launch()

    def open(self, path: Path, wait=2500):
        pg = self.b.new_page(viewport={"width": 1500, "height": 950})
        pg.errs = []
        pg.on("pageerror", lambda e: pg.errs.append(str(e)))
        pg.on("dialog", lambda d: d.dismiss())
        pg.goto(path.as_uri(), timeout=300000)
        pg.wait_for_selector("#plot .main-svg, #plot .gl-container, #plot canvas", timeout=300000, state="attached")
        pg.wait_for_timeout(wait)
        return pg

    def close(self):
        self.b.close()
        self.pw.stop()


def jsval(pg, expr):
    return pg.evaluate("() => { try { return (%s); } catch(e) { return {__err: String(e)}; } }" % expr)


# ----------------------------------------------------------------------------------------------------- passes
def condition_rows(df, cond: dict, freq: float, temp_room_only=True):
    m = df["_x"].sub(freq).abs() < 1e-9
    for k, v in cond.items():
        col = "_g_" + k
        if col in df.columns:
            m &= df[col].astype(str) == str(v)
    if temp_room_only:
        m &= df["_temp"].astype(str).str.lower().isin(("room", "25", "25c", "25 c"))
    return df[m]


_ROOM = ("room", "25", "25c", "25 c")


class CellIndex:
    """(condition values, frequency) -> the per-DUT values, built with ONE groupby per set of condition keys instead of
    a whole-table filter per cell (the same oracle: Room rows with a measurement, repeats averaged per DUT first).
    A cell the index does not hold falls back to `condition_rows` + `dut_values`, so a rounding edge can never hide a cell."""

    def __init__(self, df, dut_keys):
        self.df, self.dut_keys, self._by_keys = df, dut_keys, {}
        self.room = df[df["_temp"].astype(str).str.lower().isin(_ROOM) & df["_v"].notna()]

    def _table(self, cols: tuple):
        if cols not in self._by_keys:
            r = self.room
            fr = {c: r[c].astype(str) for c in cols}
            fr["_xr"] = r["_x"].round(9)
            for d in self.dut_keys:
                fr[d] = r[d]
            fr["_v"] = r["_v"]
            import pandas as pd
            per_dut = pd.DataFrame(fr).groupby(list(cols) + ["_xr"] + self.dut_keys)["_v"].mean().reset_index()
            tab = {}
            for key, grp in per_dut.groupby(list(cols) + ["_xr"]):
                tab[key if isinstance(key, tuple) else (key,)] = grp["_v"].tolist()
            self._by_keys[cols] = tab
        return self._by_keys[cols]

    def values(self, cond: dict, freq: float) -> list:
        if not self.dut_keys:
            return []
        cols = tuple(sorted("_g_" + k for k in cond if "_g_" + k in self.df.columns))
        vals = tuple(str(cond[c[3:]]) for c in cols)
        hit = self._table(cols).get(vals + (round(float(freq), 9),))
        if hit is not None:
            return hit
        return list(dut_values(condition_rows(self.df, cond, freq), self.dut_keys).values())


def pass_stats(ds, src_df, group_keys, br, pages):
    """stat_summary / boxplot constants vs the independent recomputation."""
    dut_keys = [c for c in ("_g_Serial Number", "_g_Port") if c in src_df.columns]
    cell_index = CellIndex(src_df, dut_keys)
    if "_g_Serial Number" not in src_df.columns:
        info("stats", ds, "-", "no serial found", "neither Group nor a serial column names the DUT, so the oracle counts one unit per Port: n, s and quartiles are not comparable")
    for view, const, fkey in (("stat_summary", "STAT_DATA", "freq_stats"), ("boxplot", "BOX_STATS", "freq_stats")):
        if view not in pages:
            info("stats", ds, view, "no page for this view", "")
            continue
        pg = br.open(pages[view])
        data = jsval(pg, const)
        pg.close()
        if not isinstance(data, list):
            check("stats", ds, view, "constant %s readable" % const, False, data)
            continue
        ncell = nbad = 0
        for cd in data:
            cond = parse_group(cd["condition"])
            for fs in cd[fkey]:
                ncell += 1
                vals = cell_index.values({k: v for k, v in cond.items() if "_g_" + k in src_df.columns and k not in ("Serial Number", "Port")}, fs["freq"])
                if ncell % 5000 == 0:
                    print("    [stats %s/%s] %d cells so far" % (ds, view, ncell), flush=True)
                if not vals:
                    nbad += 1
                    check("stats", ds, view, "cell has source rows: %s @ %s" % (cd["condition"], fs["freq"]), False, "no source rows match")
                    continue
                o = oracle_stats(vals)
                bad = []
                if fs["n"] != o["n"]:
                    bad.append("n page %s oracle %s" % (fs["n"], o["n"]))
                for k in ("mean", "s", "q1", "q2", "q3"):
                    if fs.get(k) is not None and not num_eq(fs[k], o[k]):
                        bad.append("%s page %s oracle %.5f" % (k, fs[k], o[k]))
                pv = sorted(round(d["v"], 4) for d in fs.get("dut_vals", []))
                ov = sorted(round(v, 4) for v in vals)
                if pv and any(abs(a - b) > 1e-3 for a, b in zip(pv, ov)) or (pv and len(pv) != len(ov)):
                    bad.append("per-DUT values differ")
                check("stats", ds, view, "%s @ %s" % (cd["condition"], fs["freq"]), not bad, "; ".join(bad))
                nbad += 1 if bad else 0
        nh = {}
        for cd in data:
            for fs in cd[fkey]:
                nh[fs["n"]] = nh.get(fs["n"], 0) + 1
        info("stats", ds, view, "cells audited", "%d cells, %d with a difference. DUTs per cell (n: cells): %s%s" % (
            ncell, nbad, dict(sorted(nh.items())[:8]),
            "  ** every cell has n=1, so std, quartiles and tolerance intervals are degenerate here: this data set only proves n, mean/value and min/max **" if set(nh) <= {1} else ""))
        check("stats", ds, view, "at least one cell audited", ncell > 0, "no cells found in %s" % const)
        # independent of the oracle: the oracle and the page read the same data, so a bad value in it would agree on both sides
        huge = huge_cells(data, fkey)
        check("stats", ds, view, "no cell statistic or DUT value is beyond +-1e30 (the instrument's 9.91E+37 'not a number' must never reach a statistic)",
              not huge, "%d cells, e.g. %s" % (len(huge), huge[:2]))


def pass_cross(ds, src_df, br, pages):
    """The same (condition, freq) must carry the same n / mean in stat_summary and boxplot (both are per-DUT aggregates)."""
    need = ("stat_summary", "boxplot")
    if not all(v in pages for v in need):
        info("cross", ds, "-", "skipped", "needs stat_summary and boxplot pages")
        return
    got = {}
    for view, const in (("stat_summary", "STAT_DATA"), ("boxplot", "BOX_STATS")):
        pg = br.open(pages[view])
        data = jsval(pg, const)
        pg.close()
        got[view] = {(cd["condition"], fs["freq"]): fs for cd in data for fs in cd["freq_stats"]} if isinstance(data, list) else {}
    both = set(got["stat_summary"]) & set(got["boxplot"])
    only = set(got["stat_summary"]) ^ set(got["boxplot"])
    check("cross", ds, "stat_summary|boxplot", "same set of (condition, frequency) cells", not only, "%d cells in only one view, e.g. %s" % (len(only), sorted(only)[:2]))
    for key in sorted(both):
        a, b = got["stat_summary"][key], got["boxplot"][key]
        bad = [k for k in ("n", "mean", "s", "q1", "q2", "q3") if not num_eq(a.get(k), b.get(k))]
        check("cross", ds, "stat_summary|boxplot", "%s @ %s agrees" % key, not bad, ", ".join("%s: %s vs %s" % (k, a.get(k), b.get(k)) for k in bad))
    info("cross", ds, "stat_summary|boxplot", "cells compared", str(len(both)))


def band_assign(x: float, bands: list[dict]):
    hits = []
    top = max(b["hi"] for b in bands)
    for b in bands:
        if b["lo"] <= x < b["hi"] or (b["hi"] == top and x == top):
            hits.append(b["name"])
    return hits


def pass_bands(ds, src_df, bands_json: Path | None, br, pages):
    import padb_bands  # noqa: F401  (the Python rule the pages are pinned to)
    if not bands_json or not bands_json.exists():
        info("bands", ds, "-", "skipped", "no named-band file for this data set")
        return
    bj = json.loads(bands_json.read_text(encoding="utf-8"))
    to_x = {"Hz": 1.0, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9}          # band-file unit -> Hz
    xu = src_df.attrs.get("xunit", "MHz")
    k = to_x.get(bj.get("unit", xu), 1.0) / to_x[xu]                # band-file number -> the data's x unit
    bands = [dict(b, lo=b["lo"] * k, hi=b["hi"] * k) for b in bj["bands"]]
    info("bands", ds, "-", "band file", "unit %s, data x in %s, factor %g, %d bands covering %g..%g" % (bj.get("unit"), xu, k, len(bands), min(b["lo"] for b in bands), max(b["hi"] for b in bands)))
    xs = sorted(src_df["_x"].unique())
    lo_all, hi_all = min(b["lo"] for b in bands), max(b["hi"] for b in bands)
    inside = [x for x in xs if lo_all <= x <= hi_all]
    outside = [x for x in xs if not (lo_all <= x <= hi_all)]
    miss = [x for x in inside if not band_assign(x, bands)]
    multi = [x for x in xs if len(band_assign(x, bands)) > 1]
    check("bands", ds, "-", "every x value inside the banded range lands in exactly one band (edge rule lo <= x < hi, top edge kept)", not miss and not multi,
          "unassigned %s, in several %s" % (miss[:5], multi[:5]))
    xnames = {x: band_assign(x, bands) for x in xs}          # the band rule once per DISTINCT x, not once per row
    in_band = {b["name"]: [x for x in xs if b["name"] in xnames[x]] for b in bands}
    n_out = int((~src_df["_x"].between(lo_all, hi_all)).sum())
    info("bands", ds, "-", "rows outside every band", "%d of %d rows (%d distinct x, e.g. %s) lie outside the band file's range %g..%g and belong to no band view"
         % (n_out, len(src_df), len(outside), [float(x) for x in outside[:4]], lo_all, hi_all))
    tot = sum(int(src_df["_x"].isin(in_band[b["name"]]).sum()) for b in bands)
    check("bands", ds, "-", "band row counts + rows outside the banded range == the whole data set", tot + n_out == len(src_df), "%d + %d vs %d" % (tot, n_out, len(src_df)))
    edges = sorted({b["lo"] for b in bands} | {b["hi"] for b in bands})
    for e in edges:
        if e in set(xs):
            who = [b["name"] for b in bands if b["name"] in band_assign(e, bands)]
            check("bands", ds, "-", "edge value %g sits in exactly one band" % e, len(who) == 1, who)
    # the pages: each named band's row count in the scatter page's DATA == the source's
    if "scatter" in pages:
        pg = br.open(pages["scatter"])
        xsp = jsval(pg, "DATA.map(function(r){return r.Frequency_MHz;})")
        pg.close()
        if isinstance(xsp, list):
            for b in bands:
                page_n = sum(1 for x in xsp if b["name"] in xnames.get(float(x), band_assign(float(x), bands)))
                src_n = int(src_df["_x"].isin(in_band[b["name"]]).sum())
                check("bands", ds, "scatter", "band %s: rows on the page == rows in the source" % b["name"], page_n == src_n, "%d vs %d" % (page_n, src_n))

    # band window: stepping to a band shows exactly the band's rows -- first..last data x of the band (the edge rule lo <= x < hi),
    # so a value ON the upper edge belongs to the next band and must not be drawn here
    if "scatter" in pages:
        pg = br.open(pages["scatter"])
        for b in bands:
            sub = src_df[src_df["_x"].isin(in_band[b["name"]])]
            if not len(sub):
                continue
            lo, hi = float(sub["_x"].min()), float(sub["_x"].max())
            pg.evaluate("""([lo,hi])=>{ document.getElementById('freq_lo').value=lo; document.getElementById('freq_hi').value=hi;
              var a=document.getElementById('freq_lo_txt'), c=document.getElementById('freq_hi_txt'); if(a) a.value=lo; if(c) c.value=hi; update(); }""", [lo, hi])
            pg.wait_for_timeout(500)
            o = jsval(pg, SCAT_ORACLE)
            check("bands", ds, "scatter", "stepping to band %s (%g..%g): points drawn == the band's source rows (%d)" % (b["name"], lo, hi, len(sub)),
                  isinstance(o, dict) and o["got"] == len(sub), o)
        pg.close()

SCAT_ORACLE = """(function(){
  var tl=document.getElementById('freq_lo_txt'), th=document.getElementById('freq_hi_txt');   /* the window the user reads and types: the boxes (the sliders are stepped) */
  var lo=(tl&&tl.value!=='')?parseFloat(tl.value):+document.getElementById('freq_lo').value, hi=(th&&th.value!=='')?parseFloat(th.value):+document.getElementById('freq_hi').value, st={};
  document.querySelectorAll('.fchk').forEach(function(e){ (st[e.dataset.col]=st[e.dataset.col]||{})[e.value]=e.checked; });
  var want=0, env={}, haveEnv=false;
  document.querySelectorAll('.env_chk').forEach(function(e){ env[e.value]=e.checked; haveEnv=true; });
  function tmap(t){ var m=/^\\s*(-?[\\d.]+)\\s*Deg\\s*C/i.exec(String(t)); return m?((+m[1])+'\\u00b0C'):String(t); }
  DATA.forEach(function(r){
    var ok=r.Frequency_MHz>=lo-1e-9&&r.Frequency_MHz<=hi+1e-9;
    if(ok&&haveEnv&&r.Test_Step!==undefined&&env[tmap(r.Test_Step)]===false) ok=false;
    if(ok) for(var c in st){ if(st[c][String(r[c])]===false){ ok=false; break; } }
    if(ok) want++; });
  var g=document.getElementById('plot'), got=0;
  (g.data||[]).forEach(function(t){ if(t.x && !/^Spec|limit|Limit/.test(t.name||'')) got+=t.x.length; });
  return {want:want,got:got}; })()"""


SETTLE_LIMIT_MS = 30000        # how long the scatter oracle waits for a slow redraw to show the selected rows before calling it a mismatch
SETTLE_STEP_MS = 250


def settled_oracle(pg, limit_ms: int = None, step_ms: int = None):
    """The scatter oracle, read again until the plot agrees with the checkboxes or the time runs out -> (oracle, ms waited).
    A page with hundreds of thousands of points redraws for longer than any fixed pause; reading it early looks exactly like a
    filter that did nothing.  Draw modes lines/sticks only bound the count (see the caller), so they settle on that bound."""
    limit_ms = SETTLE_LIMIT_MS if limit_ms is None else limit_ms
    step_ms = SETTLE_STEP_MS if step_ms is None else step_ms
    waited = 0
    while True:
        o = jsval(pg, SCAT_ORACLE)
        if not isinstance(o, dict):
            return o, waited
        mode = jsval(pg, "document.getElementById('drawmode')?document.getElementById('drawmode').value:''")
        if mode in ("lines", "sticks"):
            done = (o["got"] > 0 or o["want"] == 0) and o["got"] <= 3 * max(o["want"], 1)
        else:
            done = o["want"] == o["got"]
        if done or waited >= limit_ms:
            return o, waited
        pg.wait_for_timeout(step_ms)
        waited += step_ms


BIG_SCATTER_ROWS = 100000     # a data set with more rows than this gets a SAMPLE of each page's controls (every one redraws every point or re-aggregates every cell)
SAMPLE_PER_KIND = {"select": 8, "check": 10, "range": 6}


def sample_controls(ctl: list, per_kind: dict) -> list:
    """At most per_kind[kind] controls of each kind, evenly spread and always including the first and last; document order kept."""
    out = []
    for kind, cap in per_kind.items():
        same = [c for c in ctl if c["t"] == kind]
        if len(same) <= cap:
            out += same
        else:
            idx = sorted({round(i * (len(same) - 1) / (cap - 1)) for i in range(cap)})
            out += [same[i] for i in idx]
    keep = {id(c) for c in out}
    return [c for c in ctl if id(c) in keep]


def random_sample_controls(ctl: list, n: int, rng) -> list:
    """n controls drawn at random (a different n each run unless the seed is given); all of them when there are n or fewer.
    Document order is kept so the page is walked top to bottom."""
    if n <= 0 or len(ctl) <= n:
        return list(ctl)
    keep = set(int(i) for i in rng.choice(len(ctl), size=n, replace=False))
    return [c for i, c in enumerate(ctl) if i in keep]


def pass_controls(ds, src_df, br, pages, full_controls=False, sample_n=0, rng=None):
    """Exercise every control; after every action: no error, plot still there, and (scatter) points drawn == the rows the
    checkboxes + frequency window select from the page's raw rows.  Controls that never change the page are listed."""
    for view, path in pages.items():
        pg = br.open(path)
        base_err = len(pg.errs)
        if view == "scatter":
            raw = jsval(pg, "DATA.map(function(r){return [r.Frequency_MHz, r.Value];})")
            ok = isinstance(raw, list) and len(raw) == len(src_df)
            check("controls", ds, view, "the page's raw rows == the source rows (count)", ok, "%s vs %d" % (len(raw) if isinstance(raw, list) else raw, len(src_df)))
            if ok:
                a = sorted((float(x), float(v)) for x, v in raw)
                b = sorted(zip(src_df["_x"].astype(float), src_df["_v"].astype(float)))
                bad = [(p_, q_) for p_, q_ in zip(a, b) if abs(p_[0] - q_[0]) > 1e-6 or not value_close(p_[1], q_[1])]
                check("controls", ds, view, "the page's raw (x, value) pairs == the source's, row for row (value tolerance 2e-4 absolute or 1e-6 relative: the page stores 4 decimals and float32)", not bad,
                      "%d differ, first %s" % (len(bad), bad[:1]))
        ctl = pg.evaluate("""() => {
          var out=[];
          document.querySelectorAll('select').forEach(function(e,i){ out.push({t:'select',id:e.id||('#sel'+i),n:e.options.length}); });
          document.querySelectorAll('input[type=checkbox]').forEach(function(e,i){ out.push({t:'check',id:e.id||((e.dataset.col||e.className)+'='+e.value),dis:e.disabled}); });
          document.querySelectorAll('input[type=range]').forEach(function(e,i){ out.push({t:'range',id:e.id||('#rng'+i)}); });
          return out; }""")
        npts0 = _plotted(pg)
        exercised = 0
        settle_ms = []
        inert = []
        total_ctl = len(ctl)
        ctl_all = ctl
        if sample_n and rng is not None and not full_controls:
            ctl = random_sample_controls(ctl, sample_n, rng)
            info("controls", ds, view, "random sample", "%d of %d controls were exercised (%d drawn at random for this run; the run's seed is in the report header)"
                 % (len(ctl), total_ctl, sample_n))
        elif len(src_df) > BIG_SCATTER_ROWS and not full_controls:
            ctl = sample_controls(ctl, SAMPLE_PER_KIND)
            info("controls", ds, view, "sampled", "%d rows is over %d, so %d of %d controls were exercised (up to %s per kind, evenly spread, first and last included); use --full-controls for all"
                 % (len(src_df), BIG_SCATTER_ROWS, len(ctl), total_ctl, SAMPLE_PER_KIND))
        for ci, c in enumerate(ctl):
            if ci % 5 == 0:
                print("    [controls %s/%s] control %d/%d" % (ds, view, ci, len(ctl)), flush=True)
            if c.get("dis"):
                continue
            idx = _nth(pg, None, c, 0, ctl_all)
            sigs = {_signature(pg)}
            try:
                if c["t"] == "select":
                    cur = pg.evaluate("(i)=>document.querySelectorAll('select')[i].selectedIndex", idx)
                    acts = [("select %s = option %d" % (c["id"], oi), "([i,o])=>{var e=document.querySelectorAll('select')[i]; e.selectedIndex=o; e.dispatchEvent(new Event('change',{bubbles:true}));}", [idx, oi]) for oi in range(c["n"])]
                    restore = ("([i,o])=>{var e=document.querySelectorAll('select')[i]; e.selectedIndex=o; e.dispatchEvent(new Event('change',{bubbles:true}));}", [idx, cur])
                elif c["t"] == "check":
                    js = "(i)=>{document.querySelectorAll('input[type=checkbox]')[i].click();}"
                    acts = [("checkbox %s toggled" % c["id"], js, idx), ("checkbox %s toggled back" % c["id"], js, idx)]
                    restore = None
                else:
                    orig = pg.evaluate("(i)=>document.querySelectorAll('input[type=range]')[i].value", idx)
                    js = "([i,f,o])=>{var e=document.querySelectorAll('input[type=range]')[i]; var lo=+e.min,hi=+e.max; e.value=(f===null)?o:(lo+(hi-lo)*f); e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true}));}"
                    acts = [("range %s at %s" % (c["id"], f), js, [idx, f, orig]) for f in (0.25, 0.75, None)]
                    restore = None
                for what, js, arg in acts:
                    pg.evaluate(js, arg)
                    pg.wait_for_timeout(300)
                    if view == "scatter":
                        o, waited = settled_oracle(pg)           # a 300k-point redraw outlasts the fixed wait: let it finish, as a user would
                        settle_ms.append(waited)
                    _after_action(ds, view, what, pg, base_err)
                    sigs.add(_signature(pg))
                    if view == "scatter":
                        if isinstance(o, dict):
                            mode = jsval(pg, "document.getElementById('drawmode')?document.getElementById('drawmode').value:''")
                            if mode in ("lines", "sticks"):
                                # these modes collapse repeats / draw min..max sticks by design: only bound the count
                                check("controls", ds, view, what + " (draw mode %s): points drawn within the selected rows, none lost to a filter" % mode,
                                      (o["got"] > 0 or o["want"] == 0) and o["got"] <= 3 * max(o["want"], 1), o)
                            else:
                                check("controls", ds, view, what + ": points drawn == rows the filters select", o["want"] == o["got"], o)
                if restore:
                    pg.evaluate(*restore)
                    pg.wait_for_timeout(200)
                exercised += 1
            except Exception as exc:  # noqa: BLE001
                check("controls", ds, view, "control %s can be exercised" % c["id"], False, str(exc)[:200])
            if len(sigs) == 1:
                inert.append(c["id"])
        if settle_ms:
            info("controls", ds, view, "redraw time", "after a control the plot needed up to %d ms (median %d ms) beyond the fixed 300 ms wait to show the selected rows (limit %d ms)"
                 % (max(settle_ms), sorted(settle_ms)[len(settle_ms) // 2], SETTLE_LIMIT_MS))
        errs = pg.errs[base_err:]
        check("controls", ds, view, "no page error while every control was exercised", not errs, errs[:2])
        info("controls", ds, view, "inventory", "%d controls found, %d exercised; first points drawn %s. Controls whose every value left plot AND tables unchanged (restyle-only, advisory, or dead -- review): %s"
             % (total_ctl, exercised, npts0, ", ".join(inert) if inert else "none"))
        pg.close()


def _nth(pg, sel, c, idx, ctl):
    """Index of this control among its tag's matches (the inventory was taken in document order per kind)."""
    same = [x for x in ctl if x["t"] == c["t"]]
    return same.index(c)


def _plotted(pg):
    return jsval(pg, "(function(){var g=document.getElementById('plot'); if(!g||!g.data) return -1; var n=0; g.data.forEach(function(t){ if(t.x) n+=t.x.length; }); return n;})()")


def _signature(pg):
    return jsval(pg, """(function(){var g=document.getElementById('plot');
      var t=Array.from(document.querySelectorAll('table')).filter(function(e){return e.offsetParent!==null;}).map(function(e){return e.innerText;}).join('|');
      return JSON.stringify([g&&g.data?g.data.length:0,g&&g.data?g.data.map(function(t){return t.x?t.x.length:0;}):0,g&&g.layout&&g.layout.xaxis?g.layout.xaxis.range:null,
        g&&g.data?g.data.map(function(t){return t.visible;}):0,g&&g.data?g.data.map(function(t){var a=0;(t.y||[]).forEach(function(v){if(typeof v==='number')a+=v;});return Math.round(a*1000);}):0,t.length,t.slice(0,4000)]);})()""")


def _after_action(ds, view, what, pg, base_err):
    errs = pg.errs[base_err:]
    if errs:
        check("controls", ds, view, what + ": no page error", False, errs[-1])
        pg.errs[:] = pg.errs[:base_err]
        return
    ok = jsval(pg, "(function(){var g=document.getElementById('plot'); return !!(g&&g.data&&g.layout);})()")
    check("controls", ds, view, what + ": the plot is still there", ok is True, ok)


# ----------------------------------------------------------------------------------------------------- main
def report(started, ds_done, guard_msg, passes):
    REPORTS.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    md = ["# Master audit %s" % stamp, "", "Gate: %s" % guard_msg, "Data sets: %s    Passes: %s" % (", ".join(ds_done), ", ".join(passes)),
          "Checks run: %d    Findings: %d    Elapsed: %.0f s" % (COUNT["checks"], len(FINDINGS), time.time() - started), ""]
    md.append("## Findings" if FINDINGS else "## Findings\n\nNone.")
    for f in FINDINGS:
        md.append("- **[%s / %s / %s]** %s -- %s" % (f["pass"], f["dataset"], f["view"], f["check"], f["detail"]))
    md += ["", "## Inventory and coverage notes", ""]
    for i in INFO:
        md.append("- [%s / %s / %s] %s: %s" % (i["pass"], i["dataset"], i["view"], i["check"], i["detail"]))
    (REPORTS / ("audit_%s.md" % stamp)).write_text("\n".join(md), encoding="utf-8")
    (REPORTS / ("audit_%s.json" % stamp)).write_text(json.dumps({"checks": COUNT["checks"], "findings": FINDINGS, "info": INFO, "gate": guard_msg}, indent=1), encoding="utf-8")
    return REPORTS / ("audit_%s.md" % stamp)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--datasets", default=None, help="comma list: syn1, syn2, harm (built-in path) or any registered name (default: all available)")
    ap.add_argument("--passes", default="stats,cross,bands,controls")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--full-controls", action="store_true", help="exercise EVERY control of every page even for a data set with more than %d rows (slow: hours on a million-row page)" % BIG_SCATTER_ROWS)
    ap.add_argument("--sample-controls", type=int, default=0, metavar="N", help="exercise N controls per page, drawn at random, a different N each run (0 = the fixed evenly-spread sample for big data sets, all controls for small ones)")
    ap.add_argument("--seed", type=int, default=None, help="seed for --sample-controls (default: new each run; printed and written to the report so a run can be repeated)")
    a = ap.parse_args(argv)
    import numpy as np
    seed = a.seed if a.seed is not None else int(time.time() * 1000) % (2 ** 31)
    rng = np.random.default_rng(seed) if a.sample_controls else None
    if a.sample_controls:
        print("random control sample: %d per page, seed %d (repeat with --seed %d)" % (a.sample_controls, seed, seed), flush=True)
        info("setup", "-", "-", "random control sample", "%d per page, seed %d (repeat with --seed %d)" % (a.sample_controls, seed, seed))
    try:
        sys.stdout.reconfigure(line_buffering=True)      # progress is visible while a long run is going
    except Exception:  # noqa: BLE001
        pass
    if not a.datasets:
        a.datasets = default_datasets()
    ok, why = guard()
    print("master_audit: " + ("ALLOWED -- " if ok else "REFUSED -- ") + why)
    if a.list:
        print("data sets: %s   passes: %s" % (a.datasets, a.passes))
        return 0 if ok else 2
    if not ok:
        return 2
    passes = [p for p in a.passes.split(",") if p]
    tmp = Path(tempfile.mkdtemp(prefix="master_audit_"))
    try:
        br = Browser()
    except Exception as exc:  # noqa: BLE001
        print("master_audit: no Playwright/Chromium (%s)" % exc)
        return 3
    started = time.time()
    done = []
    views = ["scatter", "boxplot", "stat_summary", "summary"]
    reg = registered_sources()
    for msg in registered_problems():
        info("setup", "registry", "-", "registered data set not usable", msg)
    try:
        for ds in [d for d in a.datasets.split(",") if d]:
            print("\n== data set %s ==" % ds)
            d = tmp / ds
            d.mkdir()
            bands = None
            if ds == "syn1":
                src = make_syn1(d)
                bands = d / "padb_viewer_bands.json"
            elif ds == "syn2":
                src = make_syn2(d)
                bands = d / "padb_viewer_bands.json"
            elif ds in reg:
                src = reg[ds]
            elif ds == "harm":
                if not HARM_CSV.exists():
                    info("setup", ds, "-", "skipped", "real Harmonics CSV not found at %s" % HARM_CSV)
                    continue
                src = HARM_CSV
            else:
                info("setup", ds, "-", "skipped", "no such data set (not syn1/syn2/harm and not in the reference registry)")
                continue
            pages = build_pages(src, d / "pages", views)
            if not pages:
                check("setup", ds, "-", "pages built", False, "no page was produced")
                continue
            if bands is None and (d / "pages" / "padb_viewer_bands.json").exists():
                bands = d / "pages" / "padb_viewer_bands.json"
            df, gk = load_source(src)
            if df.attrs.get("marker_rows"):
                info("setup", ds, "-", "instrument no-data marker in the source", "%d rows hold a value beyond +-1e30 (the SCPI 'not a number' 9.91E+37); they are no measurement and are left out, as the tool leaves them out"
                     % df.attrs["marker_rows"])
            if df.attrs.get("blank_rows"):
                info("setup", ds, "-", "rows without a measurement", "%d of the source's %d rows hold no value and are left out, as the tool leaves them out (%d rows are judged)"
                     % (df.attrs["blank_rows"], df.attrs["blank_rows"] + len(df), len(df)))
            if "stats" in passes:
                pass_stats(ds, df, gk, br, pages)
            if "cross" in passes:
                pass_cross(ds, df, br, pages)
            if "bands" in passes:
                pass_bands(ds, df, bands, br, pages)
            if "controls" in passes:
                pass_controls(ds, df, br, pages, full_controls=a.full_controls, sample_n=a.sample_controls, rng=rng)
            done.append(ds)
    finally:
        br.close()
    out = report(started, done, why, passes)
    print("\nmaster_audit: %d checks, %d finding(s). Report: %s" % (COUNT["checks"], len(FINDINGS), out))
    return 1 if FINDINGS else 0


if __name__ == "__main__":
    sys.exit(main())
