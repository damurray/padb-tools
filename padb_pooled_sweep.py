"""padb_pooled_sweep -- advisory: a numeric condition that looks like a SECOND swept axis but is pooled.

The padbloader adapter takes the swept x by name (Frequency Offset, else Frequency, ...) and keeps a condition out of Group when
it has more than MAX_COND_CARD (100) distinct values.  When a test sweeps something else at a handful of frequencies (LevAcc
"Atten Hold Power": amplitude 301 values at 12 frequencies), the many-valued sweep is neither x nor a filter, so every one of its
steps is silently pooled into each frequency.

This module only SAYS so.  It never changes the x axis, a Group key, a job or a page (the adapter's choice stays; the user picks
a different x in the Data setup panel, or sets x_col).  Pure functions, no I/O.

Rule (deliberately narrow; there is no data-only test that separates a swept axis from a measured value -- `impurity_frequency`
and `amplitude` look alike on distinct counts, per-serial grids and dependence on x -- so the rule is conservative and the
message is a hint, not a verdict):
  * the column is a numeric condition other than the chosen x,
  * it has MORE than max_card distinct values (so it was dropped from Group),
  * it has at least RATIO times the distinct values of the chosen x (it is the finer sweep),
  * its name does not mark a measured / derived value (NOT_A_SWEEP_RE).
Checked on every padbloader file on the development machine: it names the LevAcc power sweeps (amplitude 300 to 1,829 values at 12
frequencies) and nothing in the Bulleit spur or phase-noise files.
"""
from __future__ import annotations

import re

RATIO = 2.0
# measured / derived quantities that have many distinct values without being a controlled sweep
NOT_A_SWEEP_RE = re.compile(r"impurity|measured|correction|reading|actual|result|error|elapsed|time|iteration|"
                            r"serial|temperature|humidity|trace|seq|index|id$", re.I)


def find(cand, xc, n_x, max_card=100, ratio=RATIO):
    """[(column, distinct), ...] best first.  cand = {column: distinct values} of the numeric condition columns."""
    out = []
    n_x = int(n_x or 0)
    for c, d in (cand or {}).items():
        d = int(d)
        if c == xc or d <= max_card or NOT_A_SWEEP_RE.search(str(c)):
            continue
        if n_x and d < ratio * n_x:
            continue
        out.append((c, d))
    return sorted(out, key=lambda t: (-t[1], t[0]))


def message(found, x_label, n_x, label=lambda c: c):
    """One plain sentence for the report / panel; '' when nothing was found."""
    if not found:
        return ""
    cols = ", ".join("%s (%d values)" % (label(c), d) for c, d in found[:3])
    return ("%s has far more distinct values than the swept x %s (%d) and is not a filter, so each of its steps is pooled into "
            "every %s point. If it is a real sweep, pick it as the x axis in Data setup (or set x_col)."
            % (cols, x_label, int(n_x or 0), x_label))
