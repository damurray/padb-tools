#!/usr/bin/env python3
"""
padb_family_check.py -- warn when a spur analytic's NAME disagrees with what its CSV contains.

Found 2026-12-16: a pod's analytic called "Harmonics" (output Harmonics.csv) read the line-spurs algorithm, so every row had
SpurType Line_60Hz ... Line_300Hz and the page was titled "Harmonics". Nothing is wrong with the plot code; the pod pulled the
wrong test. This module only REPORTS: it reads a sample of the raw CSV and compares the family the name implies (harmonics /
line spurs / clock leakage / close-in) with the family the data says (the algorithm name in "Algorithm -> Result" and the
SpurType values in Group). It never changes data, titles or pages, and is imported by nothing the page builders depend on.

    py padb_family_check.py <csv> [--label "Harmonics"]      (exit 1 when they disagree)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

SAMPLE_ROWS = 300000

# (family key, words in a NAME that imply it, markers in the DATA that prove it)
_FAMILIES = [
    ("harmonics", ("harmonic",), ("harmonic",)),
    ("line spurs", ("line",), ("linespur", "line_")),
    ("clock leakage", ("clock", "clk"), ("clkspur", "clock")),
    ("close-in", ("close",), ("closein", "close-in", "close_in")),
]


def family_from_name(label):
    s = str(label or "").lower()
    for key, words, _ in _FAMILIES:
        if any(w in s for w in words):
            return key
    return None


def family_from_data(algorithm_text, spur_types):
    """The family the data itself names, or None when it names none of ours."""
    blob = [str(algorithm_text or "").lower()] + [str(x).lower() for x in spur_types]
    for key, _, marks in _FAMILIES:
        if any(m in b for b in blob for m in marks):
            return key
    return None


def mismatch(csv_path, label=None):
    """None when consistent or undecidable; otherwise one sentence describing the disagreement."""
    import pandas as pd
    p = Path(csv_path)
    label = label if label is not None else p.stem
    want = family_from_name(label)
    if want is None:
        return None
    try:
        d = pd.read_csv(p, nrows=SAMPLE_ROWS, low_memory=False, usecols=lambda c: c in ("Algorithm -> Result", "Group"))
    except Exception:
        return None
    if "Group" not in d.columns:
        return None
    algs = d["Algorithm -> Result"].dropna().unique()[:3] if "Algorithm -> Result" in d.columns else []
    spur = d["Group"].astype(str).str.extract(r"SpurType:\s*(\S+)")[0].dropna().unique()
    got = family_from_data(" ".join(map(str, algs)), spur)
    if got is None or got == want:
        return None
    shown = ", ".join(sorted(map(str, spur))[:6]) or "none"
    return ("'%s' implies %s but the data in %s is %s (algorithm %s; SpurType values: %s). The pod's analytic probably reads the wrong "
            "test -- the plot is faithful to the data, but its name is not."
            % (label, want, p.name, got, (str(algs[0]).split("-->")[0] if len(algs) else "unknown"), shown))


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--label")
    a = ap.parse_args(argv)
    m = mismatch(a.csv, a.label)
    print(("[WARN] " + m) if m else "[OK] name and data agree (or nothing to compare)")
    return 1 if m else 0


if __name__ == "__main__":
    sys.exit(main())
