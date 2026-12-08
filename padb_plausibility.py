"""padb_plausibility.py -- does a converted padbloader result make sense?

The adapter trusts the file's labels. A wrong label (the Hz-under-MHz x column of the harmonics dBm results) builds
plots that run cleanly and look plausible but are wrong. These checks look at the RANGES of what was converted, per
result, and say so in plain words -- they warn, never change a number and never stop a conversion.

`review(rng, dat_units, xc, xu, x_scale)` -> list of warning strings.
  rng = {datum: {"x": {col: (min, max)}, "y": (min, max), "lu": (min, max), "ll": (min, max)}}   (None = no values)
Both conversion paths build `rng` from the same facts (pandas groupby / DuckDB aggregates) and call this one function.

Rules (each a pure function of the ranges; pinned one by one in qa/qa_plausibility.py):
  Y-UNITS    a dB-family result whose values lie outside what the unit can mean (a dBm result reading 1e9)
  X-UNITS    an MHz-labelled x that is negative, or still above 1 THz after the Hz rescale
  X-SPREAD   results sharing one x column whose sweeps differ by 1000x or more (a unit mix the rescale did not catch)
  LIMITS     a limit that lies 60 dB or more away from ALL the data of its result (wrong limit set / units)
"""
import math

# plausible value ranges by units (inclusive); a result outside them is flagged. Wide on purpose: a real measurement
# never trips these, a unit or scale error almost always does.
Y_RANGE = {
    "dbc": (-250.0, 60.0),
    "dbc/hz": (-300.0, 40.0),
    "dbm": (-200.0, 90.0),
    "dbw": (-230.0, 60.0),
    "db": (-250.0, 150.0),
}
LIMIT_GAP_DB = 60.0
X_SPREAD_RATIO = 1000.0
THZ_IN_MHZ = 1.0e6


def _ok(v):
    return v is not None and isinstance(v, (int, float)) and math.isfinite(v)


def _fmt(v):
    return "%.6g" % v


def _units_key(u):
    return str(u or "").strip().lower()


def review(rng, dat_units, xc, xu, x_scale=None):
    warns = []
    x_scale = x_scale or {}
    for d in sorted(rng):
        r = rng[d]
        u = _units_key(dat_units.get(d))
        # Y-UNITS
        y = r.get("y")
        lim = Y_RANGE.get(u)
        if lim and y and _ok(y[0]) and _ok(y[1]) and (y[0] < lim[0] or y[1] > lim[1]):
            warns.append("Y-UNITS: result '%s' is in %s but its values run %s .. %s (a %s value is expected within %s .. %s) -- "
                         "check the units or scale of this result" % (d, dat_units.get(d), _fmt(y[0]), _fmt(y[1]), dat_units.get(d),
                                                                      _fmt(lim[0]), _fmt(lim[1])))
        # LIMITS (dB-family only: the gap is meaningful in dB)
        if lim and y and _ok(y[0]) and _ok(y[1]):
            lu, ll = r.get("lu"), r.get("ll")
            if lu and _ok(lu[1]) and _ok(lu[0]) and lu[1] < y[0] - LIMIT_GAP_DB:
                warns.append("LIMITS: result '%s' upper limit (max %s) is %.0f dB or more below ALL its data (min %s) -- every "
                             "point would fail; wrong limit set or units?" % (d, _fmt(lu[1]), LIMIT_GAP_DB, _fmt(y[0])))
            if ll and _ok(ll[0]) and _ok(ll[1]) and ll[0] > y[1] + LIMIT_GAP_DB:
                warns.append("LIMITS: result '%s' lower limit (min %s) is %.0f dB or more above ALL its data (max %s) -- every "
                             "point would fail; wrong limit set or units?" % (d, _fmt(ll[0]), LIMIT_GAP_DB, _fmt(y[1])))
            if lu and ll and _ok(lu[0]) and _ok(ll[1]) and lu[1] < ll[0] and lu[1] is not None:
                warns.append("LIMITS: result '%s' has every upper limit below every lower limit -- limits look swapped" % d)
    # X-UNITS / X-SPREAD on the swept x column, after the per-result rescale
    spans = {}
    for d in sorted(rng):
        xr = (rng[d].get("x") or {}).get(xc)
        if not xr or not _ok(xr[0]) or not _ok(xr[1]):
            continue
        f = x_scale.get(d, 1.0)
        lo, hi = xr[0] * f, xr[1] * f
        spans[d] = (lo, hi)
        if str(xu or "").strip().lower() == "mhz":
            if lo < 0:
                warns.append("X-UNITS: result '%s' has a negative frequency (%s MHz)" % (d, _fmt(lo)))
            if hi > THZ_IN_MHZ:
                warns.append("X-UNITS: result '%s' still reaches %s MHz after rescaling (over 1 THz) -- the x unit is wrong" % (d, _fmt(hi)))
    his = {d: s[1] for d, s in spans.items() if s[1] > 0}
    if len(his) > 1:
        big, small = max(his, key=his.get), min(his, key=his.get)
        if his[big] / his[small] >= X_SPREAD_RATIO:
            warns.append("X-SPREAD: results sweep very different x ranges on one axis ('%s' to %s, '%s' to %s) -- a unit mix?"
                         % (big, _fmt(his[big]), small, _fmt(his[small])))
    return warns
