#!/usr/bin/env python3
r"""padb_nodata.py -- the instrument's "no valid measurement" marker, defined ONCE.

SCPI instruments report "not a number" as 9.91E+37 (here usually -9.91E+37 in a dB column), and PADB writes it
through as data.  It is not a reading: left in, it makes one DUT's value -9.91e37 dBc, which is below every upper limit
(so it silently PASSES), drags a cell's mean and standard deviation to ~1e36..1e37 (n=15 with one marker gives a mean of
-6.6e36) and blows the plot's y-range up.  Found on the Harmonics data set by the master audit (2026-12-23): 153 rows of
338 189, 63 of 26 452 cells corrupted.

The tool therefore treats it exactly like INT_MAX (2147483647, `padb_plots._is_int_sentinel`): no measurement.  The test is
deliberately NARROW -- the value must lie within 9.90e37 .. 9.92e37 in magnitude (float32 reads 9.91e37 back as 9.9100002e37)
-- so an unrelated large number is never silently dropped (the lesson of the old `>= INT_MAX` test).

Every reader of a measured value uses this one definition: the page loaders (`padb_plots._sfloat`), the viewer's DuckDB
engine (`padb_core/engine.py`), its pandas engine (`padb_viewer.py`) and the streaming loader (`padb_loader_stream.py`).
A value that carries no marker is untouched, so data without the marker builds byte-identical output.
"""
from __future__ import annotations

LO = 9.90e37
HI = 9.92e37


def is_marker(f) -> bool:
    """True for the instrument no-data marker (either sign); False for anything else, NaN included."""
    try:
        a = abs(float(f))
    except (TypeError, ValueError):
        return False
    return LO <= a <= HI


def np_mask(values):
    """Boolean numpy mask of the marker in a numeric array / Series (NaN -> False)."""
    import numpy as np
    a = np.abs(np.asarray(values, dtype=float))
    with np.errstate(invalid="ignore"):
        return (a >= LO) & (a <= HI)


def sql_is_marker(expr: str) -> str:
    """The same test as a DuckDB boolean expression over a DOUBLE expression."""
    return "(abs(%s) BETWEEN %r AND %r)" % (expr, LO, HI)
