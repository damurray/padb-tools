"""qa_gf_busy -- every Global Filter button runs behind the "busy" chip (2026-12-31).

The boxplot's Set filter as GF / Set outliers as GF / Keep only buttons already did (2026-12-28). The same wait showed on the
other Global Filter buttons: the Clear global filter button of every view, Set delta outliers as GF, and the auto-filter /
recommendation buttons (Apply, Also filter checked, Remove auto-filter, Apply recommendation, Run recommended workflow). A pin
on the BUILT pages: each of those onclick handlers goes through PADB_busyRun, none calls its function bare.
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import qa_segment_steps_views as Q  # noqa: E402

_PASS: list = []
_FAIL: list = []


def check(desc, ok, detail=""):
    (_PASS if ok else _FAIL).append(desc)
    print(("  PASS  " if ok else "  FAIL  ") + desc + ("" if ok or not detail else " -- " + str(detail)[:200]))


BARE = ["clearScatterGlobalFilter", "clearDistGlobalFilter", "clearStatGlobalFilter", "clearGlobalFilter", "applyDeltaGlobalFilter", "boxRemoveAuto"]
WRAPPED = {
    "scatter": ["clearScatterGlobalFilter"],
    "distribution": ["clearDistGlobalFilter"],
    "stat_summary": ["clearStatGlobalFilter"],
    "boxplot": ["clearGlobalFilter", "applyDeltaGlobalFilter", "boxRemoveAuto"],
}
AF_PARTS = ["'+applyFn+'", "'+ctx.removeFn+'", "'+ctx.affirmFn+'", "'+ctx.applyRecFn+'", "'+ctx.runFn+'"]


def main() -> int:
    print("qa_gf_busy")
    tmp = Path(tempfile.mkdtemp(prefix="gf_busy_"))
    import padb_v2 as V
    for view, fns in WRAPPED.items():
        if view == "scatter":
            cfg = {"title": "s", "x_unit": "MHz", "y_label": "L", "spec_direction": "hi", "scatter_decimate": "off"}
            Q.make_page  # noqa: B018 (keep the import used)
            import pandas as pd
            rows = [("Serial Number: S%d  SpurType: A  Port: RF1  Test Step: Room  Upper Spec (<=): -60.00" % i, x, -80.0, "S%d" % i, -60.0) for i in (1, 2) for x in (1.0, 2.0, 3.0)]
            df = pd.DataFrame(rows, columns=["Group", "Frequency (MHz)", "Level (dBc)", "Serial Number", "Upper Limit (<=)"])
            csv = tmp / "s.csv"
            df.to_csv(csv, index=False)
            out = tmp / "s.html"
            V.render_scatter(V.load_scatter(csv, cfg), cfg, out)
        else:
            out = Q.make_page(tmp, view, "flat")
        html = out.read_text(encoding="utf-8", errors="replace")
        for fn in fns:
            wrapped = "PADB_busyRun(&quot;" in html and re.search(r'onclick="PADB_busyRun\(&quot;[^"]*?&quot;,%s\)"' % re.escape(fn), html) is not None
            bare = ('onclick="%s()"' % fn) in html
            check("GB-WRAPPED  %-12s %s goes through PADB_busyRun" % (view, fn), wrapped and not bare, (wrapped, bare))
    # the shared auto-filter / recommendation buttons live in the JS prelude of every view's page
    src = (HERE / "padb_plots.py").read_text(encoding="utf-8", errors="replace")
    for part in AF_PARTS:
        bare = ('onclick="' + part + '()"') in src
        wrapped = ('function(){' + part + '();})"') in src
        check("GB-WRAPPED  shared      %s button goes through PADB_busyRun" % part, wrapped and not bare, (wrapped, bare))
    print("\nPASS=%d FAIL=%d" % (len(_PASS), len(_FAIL)))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
