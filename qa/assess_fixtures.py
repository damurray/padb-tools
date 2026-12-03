r"""assess_fixtures.py -- synthetic PADB-style datasets with KNOWN yields and KNOWN problem units for the v4.0
spec-assessment stages (docs/V4_PLAN.md).

Everything is deterministic (no random numbers) and every expected result is stated BY CONSTRUCTION in `truth`, so a
stage's check compares the real code to something that was never produced by that code.

Layout: 4 datasheet bands x 2 modes x 2 runs x 12 serials, one swept x (Frequency (MHz)), one dBc value column with a
per-band upper limit (a step mask). Normal units sit 5..6 dB inside the limit. The 12 serials are the cast:

    US001  fails EVERY point (all runs, bands, modes)             -> re-run (a test / fixture problem)
    US002  fails every point of run 1 only; run 2 is clean        -> re-run (fails in some runs only)
    US003  repeatable high outlier in EVERY slice (+5.5 dB: fails some points of both runs)   -> remove (all slices)
    US004  the same, in the High band only                        -> remove in High only
    US005  the same, in Mode 2 only                               -> remove in Mode 2 only
    US006  PASSES everywhere but sits ~9 dB below its peers       -> statistical outlier, NOT a failure (keep, flagged)
    US007-US010  all fail at ONE frequency (480 MHz, Mid band)    -> common cause: never an auto-removal
    US011, US012 clean

(Stage 2 note: the outliers originally sat +12 dB and so failed EVERY point like US001, which left nothing to tell a
fixture problem from a defective unit; at +5.5 they fail some points in every run, which is what a repeatable unit
defect looks like. The unit-level yields in `make_truth` are unchanged by this.)

The Top band is measured on US001..US003 only: with fewer than min_units_per_slice units it is INCONCLUSIVE.
"""
from __future__ import annotations

import json
from pathlib import Path

BANDS = [  # name, lo, hi (MHz); a band owns its lower edge (lo <= x < hi), the top band keeps its upper edge
    ("Low", 100.0, 300.0),
    ("Mid", 300.0, 600.0),
    ("High", 600.0, 1000.0),
    ("Top", 1000.0, 1200.0),
]
LIMIT = {"Low": -50.0, "Mid": -55.0, "High": -60.0, "Top": -60.0}      # Upper Limit (<=) per band
FREQS = {"Low": [100.0 + 30 * i for i in range(7)],                    # 100 .. 280
         "Mid": [300.0 + 30 * i for i in range(10)],                   # 300 .. 570  (300 sits ON the band edge; 480 is in here)
         "High": [610.0 + 30 * i for i in range(13)],                  # 610 .. 970
         "Top": [1010.0, 1100.0, 1190.0]}
MODES = ("1", "2")
RUNS = ("2026-07-22 10:00:00", "2026-08-05 10:00:00")
SERIALS = ["US%03d" % i for i in range(1, 13)]
TOP_SERIALS = ["US001", "US002", "US003"]
SYSTEMIC_FREQ = 480.0
SYSTEMIC_SERIALS = ["US007", "US008", "US009", "US010"]
X_COL, Y_COL = "Frequency (MHz)", "Spur (dBc)"
HI_COL = "Upper Limit (<=)"
SPEC_COL, UNC_COL = "Upper Spec (<=)", "Upper Uncertainty (dB)"
UNC = {"Low": 1.0, "Mid": 2.3, "High": 1.0, "Top": 1.5}      # stored uncertainty per band (with_unc=True): spec = limit + uncertainty
MIN_UNITS = 6
OUTLIER_SHIFT = 5.5      # dB above the normal level for the repeatable-outlier units (US003-US005): marginal, fails some points in every run


def band_of(x):
    for i, (n, lo, hi) in enumerate(BANDS):
        if lo <= x < hi or (i == len(BANDS) - 1 and x == hi):
            return n
    return None


def _normal(limit, s_i, f_i, mode, run):
    jit = ((s_i * 7 + f_i * 3 + int(mode) * 5 + run * 11) % 10) / 10.0     # 0.0 .. 0.9
    return limit - 5.0 - jit                                              # limit-5.9 .. limit-5.0 (never fails)


def value_for(serial, band, f, f_i, mode, run):
    """The one place the cast's behaviour is defined."""
    s_i = SERIALS.index(serial)
    lim = LIMIT[band]
    v = _normal(lim, s_i, f_i, mode, run)
    if serial == "US001":
        v = lim + 3.0
    elif serial == "US002" and run == 0:
        v = lim + 3.0
    elif serial == "US003":
        v = v + OUTLIER_SHIFT             # normal+5.5 = limit-0.4 .. limit+0.5: fails SOME points, in every run
    elif serial == "US004" and band == "High":
        v = v + OUTLIER_SHIFT
    elif serial == "US005" and mode == "2":
        v = v + OUTLIER_SHIFT
    elif serial == "US006":
        v = v - 9.0
    elif serial in SYSTEMIC_SERIALS and f == SYSTEMIC_FREQ:
        v = lim + 4.0
    return round(v, 2)


STATION_B = ("US003", "US004", "US005")      # with_station=True: the three repeatable-outlier units were all tested on station ST-B; everyone else on ST-A


def station_of(serial):
    return "ST-B" if serial in STATION_B else "ST-A"


def make_rows(with_unc=False, with_station=False):
    """-> list of dict rows in the PADB scatter-CSV layout. with_unc=True adds the Upper Spec / Upper Uncertainty columns
    (spec = limit + uncertainty exactly, as the database stores them); the limit and values are unchanged."""
    rows = []
    for band, _lo, _hi in BANDS:
        serials = TOP_SERIALS if band == "Top" else SERIALS
        for serial in serials:
            for mode in MODES:
                for run, stamp in enumerate(RUNS):
                    for f_i, f in enumerate(FREQS[band]):
                        rows.append({
                            "Analysis Type": "ScatterPlot", "Model(s)": "SG6311A",
                            "Algorithm -> Result": "Spur", "Units": "dBc",
                            "Group": "Mode: %s  Test Run Datetime: %s  Test Event Status: P" % (mode, stamp),
                            "Serial Number": serial, X_COL: f, Y_COL: value_for(serial, band, f, f_i, mode, run),
                            HI_COL: LIMIT[band], "Test Step": "Room"})
                        if with_station:
                            rows[-1]["Test Station"] = station_of(serial)
                        if with_unc:
                            rows[-1][SPEC_COL] = round(LIMIT[band] + UNC[band], 2)
                            rows[-1][UNC_COL] = UNC[band]
    return rows


def make_truth():
    """Expected results BY CONSTRUCTION (not by counting the generated rows)."""
    fail_units, n_units = {}, {}
    for band, _lo, _hi in BANDS:
        serials = TOP_SERIALS if band == "Top" else SERIALS
        for mode in MODES:
            f = set()
            for s in serials:
                if s in ("US001", "US002", "US003"):
                    f.add(s)
                if s == "US004" and band == "High":
                    f.add(s)
                if s == "US005" and mode == "2":
                    f.add(s)
                if s in SYSTEMIC_SERIALS and band == "Mid":
                    f.add(s)
            fail_units[(band, mode)] = sorted(f)
            n_units[(band, mode)] = len(serials)
    unit_yield = {k: 1.0 - len(fail_units[k]) / n_units[k] for k in fail_units}
    return {
        "n_serials": len(SERIALS), "n_units": n_units, "fail_units": fail_units, "unit_yield": unit_yield,
        "inconclusive": sorted(k for k in n_units if n_units[k] < MIN_UNITS),
        "systemic": {"freq": SYSTEMIC_FREQ, "band": "Mid", "serials": list(SYSTEMIC_SERIALS)},
        "stat_outlier_pass": ["US006"],
        "expect": {"rerun": ["US001", "US002"],
                   "remove": {"US003": "all slices", "US004": "High (both modes)", "US005": "Mode 2 (all bands)"},
                   "never_auto_remove": list(SYSTEMIC_SERIALS), "clean": ["US011", "US012"]},
        "run_fail": {("US001", 0): True, ("US001", 1): True, ("US002", 0): True, ("US002", 1): False},
    }


def bands_doc():
    """A band file padb_bands.load_bands_file reads (unit MHz)."""
    return {"unit": "MHz", "bands": [{"name": n, "lo": lo, "hi": hi} for n, lo, hi in BANDS]}


def write_all(folder, with_unc=False, with_station=False):
    """Write the fixture to `folder`; -> {csv, parquet, bands, job} paths."""
    import pandas as pd
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(make_rows(with_unc, with_station))
    csv, pq_, bands = folder / "assess_fixture.csv", folder / "assess_fixture.parquet", folder / "bands.json"
    df.to_csv(csv, index=False)
    df.astype(str).to_parquet(pq_, index=False)          # same all-string layout padb-tools' own sidecar has
    bands.write_text(json.dumps(bands_doc(), indent=2), encoding="utf-8")
    job = folder / "assess_fixture_assess_job.json"
    job.write_text(json.dumps({"analysis": "spec_assessment", "description": "assess fixture",
                               "parquet_path": "assess_fixture.parquet", "x_col": X_COL, "x_label": X_COL,
                               "x_unit": "MHz", "results_dir": "assess_fixture_results"}, indent=2), encoding="utf-8")
    return {"csv": csv, "parquet": pq_, "bands": bands, "job": job}
